# VA-VMS Pipeline: System Architecture

This document provides a comprehensive end-to-end overview of the VA-VMS Pipeline architecture, detailing the data flow, communication protocols, and resilience mechanisms.

---

## 1. System Overview

The **VA-VMS Pipeline** is a specialized middleware service designed to ingest event data from Video Analytics (VA) servers and deliver it reliably to Video Management Systems (VMS). It acts as a resilient buffer, protocol converter, and monitoring hub.

### High-Level Block Diagram

```mermaid
graph TD
    subgraph "External VA Source"
        VA[VA Server]
    end

    subgraph "VA-VMS Pipeline (This Service)"
        Receiver[VA Data Receiver Thread]
        DB[(SQLite DB + Disk)]
        Dispatcher[VMS Server Thread]
        API[FastAPI Monitoring]
    end

    subgraph "External VMS Clients"
        VMS1[VMS Client A]
        VMS2[VMS Client B]
    end

    VA -- custom binary/TCP --> Receiver
    Receiver -- Persistence --> DB
    DB -- Poll Pending --> Dispatcher
    Dispatcher -- Async ACK Protocol / TCP --> VMS1
    Dispatcher -- Async ACK Protocol / TCP --> VMS2
    API -- Read Context --> DB
```

---

## 2. Core Components

### A. VA Data Receiver (`VADataReceiver`)
The "Ingestion" engine. It runs as a dedicated background thread.
- **Protocol**: Custom binary TCP protocol using `ctypes` mappings.
- **Responsibility**: 
    - Establishes a client connection to the remote VA server.
    - Decodes variable-length packets containing header metadata, secondary info structs, and JPEG images.
    - Performs initial data integrity checks.
- **Resilience**: Implements a self-healing retry loop. If the VA server disconnects, the receiver attempts to reconnect every 5 seconds.

### B. Persistence Layer (SQLite + Local Storage)
The system uses a "Store-and-Forward" model.
- **SQLite (WAL Mode)**: Stores all event metadata. Write-Ahead Logging (WAL) mode is enabled to support high-concurrency between the Receiver (writer) and the Dispatcher/API (readers).
- **Local Disk**: Image payloads are saved as `.jpg` files instead of database BLOBs to maintain high performance and small DB size.
- **Tracking**: Uses a `sent_status` column (Pending, Sent, Failed) to manage the delivery lifecycle.

### C. VMS Server (`VMSTCPServer`)
The "Delivery" engine. Acts as a multi-client TCP server.
- **Architecture**: **Fire-and-Forget Sender + Async ACK Listener**.
- **Sender Loop**: Polls the database for events where `sent_status = 0`. It packs the data back into the original binary wire format and transmits it to all connected VMS clients.
- **ACK Listener**: For every client that connects, a dedicated thread is spawned to listen for acknowledgment strings (e.g., `ACK:SUCCESS:<instance_id>`).
- **Cleanup**: Upon receiving a `SUCCESS` ACK, the system deletes both the database record and the associated image file to free up resources.

### D. FastAPI Application
The "Monitoring and Management" interface.
- Provides a REST interface for health checks.
- Exposes historical event logs for debugging and audit purposes.
- Manages the lifecycle of background threads (Startup/Shutdown).

---

## 3. Data Flow (End-to-End)

1.  **Ingestion**: VA Server sends a binary packet consisting of a `Length (4-bytes)` + `Header Struct` + `Payload (Image + Info)`.
2.  **Processing**: `VADataReceiver` parses the binary stream. It generates a unique `instance_id` for tracking.
3.  **Persistence**:
    - Image is written to `/events/event_ch<id>_<ts>.jpg`.
    - Metadata is inserted into `va_events` table with `sent_status=0`.
4.  **Dispatcher Selection**: `VMSTCPServer` finds the pending record.
5.  **Re-Serialization**: The system reconstructs the EXACT binary packet the VA server originally sent, ensuring compatibility with VMS clients downstream.
6.  **Transmission**: The packet is sent to all connected VMS clients. `sent_status` is updated to `1` (Sent).
7.  **Acknowledgment**: VMS client processes the event and sends back a string: `ACK:SUCCESS:123456789`.
8.  **Finalization**: The system matches the ID, deletes the database row, and removes the image from disk.

---

## 4. Communication Protocol

### Wire Format (Binary)
The pipeline handles a highly specific C-style structure layout:
- **Prefix**: 4-byte Big-Endian integer (Total Payload Size).
- **Header**: `EventOutput_v200` (Fixed size).
- **Meta-Size**: 4-byte cumulative size of Image + Detailed Info.
- **Sub-Structs**: `EventInfo` (Coordinates) and `EventExtraData` (Attributes like Object Type, Color).

### ACK Protocol (String)
To ensure zero data loss while preventing memory leaks, the VMS-to-Pipeline communication uses a simple string-based protocol:
- **Success**: `ACK:SUCCESS:<instance_id>`
- **Retry**: `ACK:FAIL:<instance_id>`

---

## 5. Resilience & Reliability Features

| Feature | Implementation | Benefit |
| :--- | :--- | :--- |
| **Auto-Reconnect** | Heartbeat and silence detection in TCP sockets. | System recovers from network blips without manual intervention. |
| **Data Integrity** | Mandatory field validation during ingestion. | Prevents "ghost events" or corrupted packets from entering the VMS. |
| **Non-Blocking IO** | Thread-per-client model for ACKs. | A slow client doesn't block the delivery of events to other fast clients. |
| **Memory Efficiency** | Memoryview buffer management. | Zero-copy inspired reads for high-throughput binary data. |
| **Queuing** | SQLite storage of unsent events. | If VMS is down for hours, events are safely queued and sent upon reconnection. |

---

## 6. Directory Structure Logic

```text
app/
├── db/        # Storage layer (SQLAlchemy + SQLite)
├── schemas/   # API Data contracts (Pydantic)
├── tcp/       # Core protocol logic (Receiver, Server, Structs)
└── utils/     # Logging and common helpers
```
