# Tijori Lite flowcharts

These diagrams use Mermaid. They describe the request pipeline, the browser
preflight flow, document processing, and vault lifecycle.

## 1. High-level architecture

```mermaid
flowchart LR
  Browser[Browser web app] --> Gateway[FastAPI gateway]
  Extension[Chromium side panel] --> Gateway
  Gateway --> Policy[policy.yaml]
  Gateway --> Detector[detection]
  Gateway --> Vault[in-memory vault]
  Gateway --> Audit[SQLite audit metadata]
  Gateway --> Keys[keys file]
  Gateway --> Upstream[Online provider]
  Gateway --> Ollama[Local Ollama]
```

## 2. Online-provider request flow

```mermaid
flowchart TD
  A[Client request] --> B[Authenticate bearer key]
  B --> C[Enforce body size]
  C --> D[Parse and validate JSON]
  D --> E[Detect sensitive values]
  E --> F[Apply policy]
  F -->|block| G[Return 422 entity types only]
  F -->|mask or allow| H[Forward masked payload]
  H --> I[Upstream model]
  I --> J[Restore placeholders]
  J --> K[Return proof and reply]
  K --> L[Write audit row]
  G --> L
```

## 3. Local/offline request flow

```mermaid
flowchart TD
  A[Client request] --> B[Authenticate]
  B --> C[Validate and detect]
  C --> D[Apply policy]
  D -->|block| E[Return 422]
  D -->|mask or allow| F[Forward to localhost Ollama]
  F --> G[Restore placeholders in browser or gateway]
  G --> H[Return reply and proof]
  H --> I[Audit metadata only]
  Note[Data leaves only to the local model] -.-> F
```

## 4. Internal pipeline sequence

```mermaid
sequenceDiagram
  participant C as Client
  participant G as Gateway
  participant D as Detector
  participant P as Policy
  participant V as Vault
  participant U as Upstream
  participant A as Audit
  C->>G: POST /v1/chat/completions
  G->>G: auth, size, JSON validation
  G->>D: detect(text)
  D-->>G: findings
  G->>P: resolve actions
  P-->>G: mask/block/allow
  alt block
    G->>A: audit blocked
    G-->>C: 422 entity types
  else mask or allow
    G->>V: replace values with placeholders
    G->>U: masked payload
    U-->>G: raw reply
    G->>V: restore placeholders
    G->>A: audit metadata
    G-->>C: reply and proof
  end
```

## 5. Chat preflight and automatic masking

```mermaid
flowchart TD
  A[User types or pastes] --> B[Debounce]
  B --> C[POST /ui/preflight]
  C --> D[Detect and apply policy]
  D --> E[Show sensitive data card]
  E --> F[Before masking preview]
  E --> G[After masking preview]
  D -->|blocked| H[Show blocked, do not send]
  D -->|allowed or masked| I[Send uses server pipeline]
  I --> J[Gateway proof shows Before and After]
```

## 6. Document upload flow

```mermaid
flowchart TD
  A[Upload file] --> B[Extract text]
  B --> C[Detect sensitive values]
  C --> D[Apply policy]
  D -->|blocked| E[Return blocked, no masked copy]
  D -->|mask or allow| F[Return masked document]
  F --> G[Optional chat context]
  G --> H[Context excluded when blocked]
```

## 7. Vault and mask-session lifecycle

```mermaid
flowchart TD
  A[Create vault for request] --> B[Issue placeholders]
  B --> C[Forward masked text]
  C --> D[Restore in reply]
  D --> E[Drop vault]
  F[Mask session] --> G[TTL and key binding]
  G --> H[Restore through /ui/restore]
  H --> I[Expire or evict]
  J[Fail closed] --> K[Detector or policy error]
  K --> L[No upstream call, no audit text]
```
PY