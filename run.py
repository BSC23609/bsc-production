"""Start the app with the port from config.ini:  python run.py"""
import uvicorn

from app.config import settings

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.port, proxy_headers=True, forwarded_allow_ips="*",
                log_level="warning", access_log=False)   # small log: only warnings / errors
