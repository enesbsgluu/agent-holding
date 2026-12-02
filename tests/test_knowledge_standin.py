"""The public stand-in for the knowledge layer (data/gold/marketing/knowledge_standin.yaml) must not drift from the
private layer: same mechanism ids, same evidence tiers. Skipped when the private layer is not checked out (CI)."""
import pytest
import yaml

from agent_holding.evals.marketing_gold import GOLD
from agent_holding.runtime.knowledge import knowledge_dir, load_knowledge

STANDIN = yaml.safe_load((GOLD / "knowledge_standin.yaml").read_text(encoding="utf-8"))


def test_the_standin_holds_only_ids_tiers_and_public_myth_phrases():
    assert set(STANDIN) == {"_about", "mechanisms", "myth_phrases"}
    assert set(STANDIN["mechanisms"].values()) <= {"robust", "conditional", "contested", "weak", "conceptual"}
    assert all(isinstance(v, str) for v in STANDIN["mechanisms"].values())   # a tier, nothing else per mechanism


@pytest.mark.skipif(not (knowledge_dir() / "behaviour" / "mechanisms.yaml").is_file(),
                    reason="private knowledge layer not present")
def test_the_standin_matches_the_private_layer():
    assert STANDIN["mechanisms"] == load_knowledge()["mechanisms"]
