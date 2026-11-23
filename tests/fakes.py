"""Stand-ins shared by the API tests: a scripted Claude client and a sample reading."""

import io
import json
from types import SimpleNamespace

from PIL import Image


class _Stream:
    def __init__(self, final):
        self.final = final

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.final


class ScriptedClaude:
    """Returns queued JSON responses in order; records every request."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        """Like client.beta.messages.stream(): a context manager with get_final_message()."""
        return _Stream(self._create(**kw))

    def _create(self, **kw):
        self.requests.append(kw)
        data = self.responses.pop(0)
        return SimpleNamespace(
            stop_reason="end_turn",
            model=kw["model"],
            content=[SimpleNamespace(type="text", text=json.dumps(data))],
            usage=SimpleNamespace(input_tokens=7000, output_tokens=900),
        )


# Two mono pressings share PMC 1300 in the fixtures (releases 6 and 7): only the
# label colour in their notes tells them apart.
EXTRACTION = {
    "artist": "The Larks",
    "title": "Sea Songs",
    "labels": [{"name": "Parlophone", "catno": "PMC 1300"}],
    "catalog_numbers": ["PMC 1300"],
    "barcode_digits": None,
    "matrix": [],
    "tracks": [],
    "year": None,
    "country": None,
    "disc_count": 1,
    "format_notes": None,
    "mono_stereo": "mono",
    "label_design": None,
    "printed_addresses": [],
    "rights_society": None,
    "other_text": [],
    "notes": "",
    "cover_guess": None,
    "crops": [],
}


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 900), (20, 20, 20)).save(buf, "JPEG")
    return buf.getvalue()
