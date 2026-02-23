import logging
import os
from logging.handlers import TimedRotatingFileHandler

def setup_logging(log_dir: str = "logs", log_filename: str = "pipeline.log"):
    """
    Configures a centralized logging system with daily rotation.
    - rotated every day at midnight
    - keeps 5 backup files
    - logs to both console and file
    """
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)

    log_path = os.path.join(log_dir, log_filename)

    # Base formatter: [TIMESTAMP] [LEVEL] [LOGGER_NAME] MESSAGE
    formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)-8s [%(name)s] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # 1. Timed Rotating File Handler (Daily, Keep 5)
    file_handler = TimedRotatingFileHandler(
        log_path, 
        when="midnight", 
        interval=1, 
        backupCount=5,
        encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)

    # 2. Console Handler
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)

    # Root Logger Configuration
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    
    # Clear existing handlers to avoid duplicates during reloads
    if root_logger.hasHandlers():
        root_logger.handlers.clear()

    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    logging.info("Logging system initialized. Rotation: Daily, Backups: 5")
