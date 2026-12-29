"""Start the REST API with a fake Gemini, so the Postman tests are free and always get the same answers.

    python postman/fake_api.py        then http://127.0.0.1:8001/docs

Only Gemini is fake. The routes, the validation, the limits and the error handling are the real
ones, from api/main.py. Each start copies the demo property (exemplo/) to a temporary folder, so
the question counters begin at zero and nothing in dados/ is touched.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from google.genai import errors

PROJECT_FOLDER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_FOLDER))  # so "api" is found when this file is run directly

# The settings the Postman collection expects. They are set before create_api() reads them.
os.environ["GUEST_QUESTIONS_PER_HOUR"] = "3"      # low, so the 429 test needs only 4 requests
os.environ["QUESTIONS_PER_DAY"] = "100000"        # high, so the daily limit never gets in the way
os.environ["CLIENT_IP_HEADER"] = "X-Real-IP"      # lets each test pretend to be a different caller

from api.main import create_api  # noqa: E402  (must come after sys.path and the settings)


class FakeModels:
    """Stands in for client.models: picks a reply by looking at the guest's question."""

    def generate_content(self, model, contents, config=None):
        # The prompt also contains the whole guide, so look for whole test questions,
        # not for single words such as "Wi-Fi".
        if "What is the Wi-Fi password?" in contents:
            return SimpleNamespace(text="The Wi-Fi password is on the card by the router.\nSOURCE: the-house.md")
        if "SIMULATE AI ERROR" in contents:
            # 400 is a permanent error: the API does not try again and answers 502
            raise errors.APIError(400, {"error": {"code": 400, "message": "fake error", "status": "TEST"}})
        return SimpleNamespace(text="That is not in the house guide. Please contact the host.\nSOURCE: none")


def main():
    with tempfile.TemporaryDirectory() as folder:
        data_folder = Path(folder) / "dados"
        shutil.copytree(PROJECT_FOLDER / "exemplo", data_folder)
        api = create_api(client=SimpleNamespace(models=FakeModels()), data_folder=data_folder)
        uvicorn.run(api, host="127.0.0.1", port=8001, log_level="warning")


if __name__ == "__main__":
    main()
