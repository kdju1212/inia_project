from __future__ import annotations

import uuid


class MockInstagramClient:
    def publish_reel(self, public_url: str, caption: str) -> str:
        return f"mock_ig_{uuid.uuid4().hex[:11]}"
