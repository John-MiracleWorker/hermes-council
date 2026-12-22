"""Four synthetic seats for the offline suite; never load a real panel."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "council/scripts"))
import council as c


def fixture():
    c.configure(
        c.settings.validate(
            {
                "moderator": "s2",
                "seats": [
                    dict(
                        provider="fixture",
                        model=f"model-{i}",
                        label=f"Seat{i}",
                        vision=i > 1,
                        evidence_bytes=cap,
                    )
                    for i, cap in enumerate([12000, 24000, 20000, 18000], 1)
                ],
            }
        )
    )
