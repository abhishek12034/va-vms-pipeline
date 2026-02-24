import uvicorn
import os
from dotenv import load_dotenv

if __name__ == "__main__":
    # --- Step 1: Initialize Environment ---
    # Load configuration from .env file if it exists (e.g., database URLs, port overrides)
    load_dotenv()
    
    # --- Step 2: Launch Application ---
    # We use Uvicorn to run our FastAPI application.
    # "app.main:app" -> Look in folder 'app', file 'main.py', for an object named 'app'.
    # host 0.0.0.0 -> Makes the service accessible from other devices in the network.
    # port 8000 -> The web port where the API and health checks will be reachable.
    # reload=True -> Automatically restarts the server when code changes (great for development).
    API_HOST = os.getenv("API_HOST", "0.0.0.0")
    API_PORT = int(os.getenv("API_PORT", 8088))
    RELOAD = os.getenv("API_RELOAD", "True").lower() == "true"

    uvicorn.run(
        "app.main:app", 
        host=API_HOST, 
        port=API_PORT, 
        reload=RELOAD,
        log_level="info"
    )
