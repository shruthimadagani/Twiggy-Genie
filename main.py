import os

import uvicorn

from twiggy.api import create_app
from twiggy.env import load_env

if __name__ == "__main__":
    load_env()
    port = int(os.getenv("PORT", "8000"))
    app = create_app()
    print(f"\n  Open this in your browser:  http://localhost:{port}\n", flush=True)
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=port)
