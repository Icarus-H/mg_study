import os
import sys
from pathlib import Path

import uvicorn

from ..store import Store
from .app import create_app, seed

if __name__ == "__main__":
    demo = "--demo" in sys.argv
    if demo:
        os.environ["MOCK_BASE_SERVICES"] = "true"
        os.environ.pop("DIFY_WENHAO_REMINDER_API_KEY", None)
        path = Path(__file__).parent / "tmp"
        path.mkdir(exist_ok=True)
        store = Store("sqlite:///" + (path / "quality.db").as_posix())
        store.demo = True
        store.install()
        seed(store)
    else:
        store = Store(os.environ["DB_DSN"])
    if "--install" in sys.argv:
        store.install()
    else:
        uvicorn.run(
            create_app(store),
            host="127.0.0.1",
            port=int(os.getenv("WENHAO_PORT", "8004")),
        )
