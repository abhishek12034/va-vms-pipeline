# VA-VMS Pipeline

The **VA-VMS Pipeline** is a specialized middleware service designed to ingest event data from Video Analytics (VA) servers and deliver it reliably to Video Management Systems (VMS).

## Documentation

For detailed information about the system architecture, please see [ARCHITECTURE.md](ARCHITECTURE.md).

For step-by-step instructions on how to deploy this service, please refer to [DEPLOYMENT.md](DEPLOYMENT.md).

## Quick Start

1. Copy the `.env.example` (or configure your `.env`) with the required `VA_HOST`, `VMS_HOST`, and `DATABASE_URL` (MySQL).
2. Ensure you have a MySQL server running and the database specified in `DATABASE_URL` created.
3. Deploy using Docker Compose:
   ```bash
   docker compose up -d --build
   ```