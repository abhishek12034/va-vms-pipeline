# VA-VMS Pipeline: System Architecture

This document provides a comprehensive end-to-end overview of the VA-VMS Pipeline architecture, detailing the data flow, communication protocols, and resilience mechanisms.

---

## 1. System Overview

The **VA-VMS Pipeline** is a specialized middleware service designed to ingest event data from Video Analytics (VA) servers and deliver it reliably to Video Management Systems (VMS). It acts as a resilient buffer, protocol converter, and monitoring hub, ensuring that if the VMS goes offline, events are natively cached in an SQLite database and continuously retried until they are firmly acknowledged.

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
        Cleanup[Cleanup/Retry Worker]
        API[FastAPI Monitoring]
    end

    subgraph "External VMS Clients"
        VMS1[VMS Client A]
        VMS2[VMS Client B]
    end

    VA -- binary TCP --> Receiver
    Receiver -- Persistence --> DB
    DB -- Poll Pending --> Dispatcher
    Dispatcher -- Native Binary Protocol --> VMS1
    VMS1 -- Async ACK Protocol --> Dispatcher
    Dispatcher -- Native Binary Protocol --> VMS2
    Cleanup -- 1-Hour Timeout Retry --> DB
    API -- Read Context --> DB
```

---

## 2. Core Components

### A. `VADataReceiver` (The Intake Node)
The "Ingestion" engine runs as a dedicated background thread.
- **Protocol**: Custom binary TCP protocol using `ctypes` mappings.
- **Storage Strategy**: Extracts JPEGs to `/events`, parses the binary schemas into JSON data, and inserts everything natively into the `VAEvent` database model.
- **Tracking ID Generation**: Discards the potentially conflicting upstream `instanceId` and generates a safe, **random 63-bit integer**. This acts as our internal collision-proof tracker while retaining strict compatibility natively inside the `ctypes.c_int64` protocol struct without breaking downstream clients.

### B. Persistence Layer (SQLite + Local Storage)
The system uses a highly available "Store-and-Forward" model.
- **SQLite (WAL Mode)**: Stores all event metadata. Write-Ahead Logging (WAL) mode supports high-concurrency between the receivers and dispatchers.
- **Local Disk**: Image payloads are saved as `.jpg` files instead of database BLOBs.
- **State Tracking**: Uses a `sent_status` column (`0 = PENDING`, `1 = SENT`, `2 = FAILED`).

### C. `VMSTCPServer` (The Fire-and-Forget Broadcaster)
The "Delivery" engine safely broadcasts to multiple clients.
- **Sender Loop**: Polls the DB for `PENDING (0)` events, reconstructs the `C-Struct` binary packet *exactly* as it came from the VA, injects the JPEGs, and transmits.
- **ACK Listener**: A highly advanced binary stream parser intercepts incoming ACKs. It natively supports 4-Byte length-prefixed strings (avoiding strict `\n` limitations) and dynamically extracts the success payload despite fragmented TCP frames.
- **Cleanup**: Upon receiving a `SUCCESS` ACK, the system deletes both the database record and the associated image file natively.

### D. FastAPI Application
- Provides a REST interface for health checks.
- Exposes historical event logs securely.

---

## 3. Data Flow (End-to-End)

1. **Ingestion**: VA Server sends a binary packet consisting of a `Length (4-bytes)` + `Header Struct` + `Payload (Image + Info)`.
2. **Processing**: `VADataReceiver` parses the binary stream and safely generates a 63-bit random Integer for `instance_id`.
3. **Persistence**:
    - Image is written to disk.
    - Metadata is inserted into `va_events` with `sent_status=0`.
4. **Broadcast**: `VMSTCPServer` finds pending records and re-serializes the exact binary packet, inserting the tracking integer into `instanceId`.
5. **Acknowledgment**: External VMS processes the event and sends back a binary size-prefixed string: `[Length Prefix]ACK:SUCCESS:461245...`
6. **Finalization**: The system parses the ACK, matches the ID, and wipes it from the DB.

---

## 4. Resilience: "Lost Event" Guardian & Background Cleanup

An automated `_cleanup_worker` continually monitors the internal database for dropped connections or stalled payloads. It implements strict rescue rules:

1. **Instant Fails:** Any event marked `FAILED (2)` is instantly retried on a 2-second heartbeat loop.
2. **Lost ACKs:** If an event is marked `SENT (1)` but misses an ACK for **over 1 Hour** (usually due to a crash immediately after sending, dropping the return TCP frame), it is automatically queried and retried securely.
3. **Hard Ceiling Cap:** Events hold a maximum attempts ceiling. We retry exactly 3 times before abandoning and permanently deleting the event payload structure to prevent endless database gridlock.
