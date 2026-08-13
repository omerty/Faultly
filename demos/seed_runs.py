import demos._bootstrap  # noqa: F401

from dotenv import load_dotenv

load_dotenv()

from agent.knowledge_base import clear_cache
from demos.main import main


if __name__ == "__main__":
    clear_cache()
    main()
