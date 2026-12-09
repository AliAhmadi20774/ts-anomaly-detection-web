# DAT import data model

```mermaid
erDiagram
    User ||..o{ MeasurementBatch : records
    User ||..o{ TestRun : records
    MeasurementBatch ||..o{ DeviceRun : contains
    DeviceRun ||..o{ TestRun : contains
    TestRun ||..o{ SignalTrace : contains
    DeviceType ||..o{ TestDefinition : defines
    DeviceType ||..o{ DeviceRun : identifies
    TestDefinition ||..o{ SignalDefinition : defines
    TestDefinition ||..o{ TestRun : defines
    SignalDefinition ||..o{ SignalTrace : defines

    User {
        bigint id PK
        string username "Personnel code"
    }
    DeviceType {
        uuid id PK
        text name
    }
    TestDefinition {
        uuid id PK
        uuid device_type_id FK
        text name
        float sample_rate_hz
    }
    SignalDefinition {
        uuid id PK
        uuid test_id FK
        text name
    }
    MeasurementBatch {
        uuid id PK
        datetime created_at "Time received"
        bigint recorded_by_id FK
    }
    DeviceRun {
        uuid id PK
        uuid batch_id FK
        uuid device_type_id FK
        string serial_number
    }
    TestRun {
        uuid id PK
        uuid test_id FK
        uuid device_run_id FK
        float sample_rate_hz "Rate at the time of recording"
        datetime executed_at "Test time"
        bigint recorded_by_id FK
        json flat_result_data "Optional results table"
        string source_operator_name
    }
    SignalTrace {
        uuid id PK
        uuid test_run_id FK
        uuid signal_definition_id FK
        float[] samples "Raw samples"
    }
```

The test run API reads `device_type` and `device_serial_number` from `DeviceRun`. `TestRun` keeps the recorded sample rate so later changes to `TestDefinition` do not change the timing of past runs.
