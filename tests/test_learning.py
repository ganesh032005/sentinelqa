from sentinelqa.learning import KnowledgeBase


def test_rule_suppression(tmp_path):
    kb = KnowledgeBase(tmp_path / "kb.json")
    for _ in range(6):
        kb.feedback("SQA028", "false_positive")
    assert kb.is_suppressed("SQA028")
    assert kb.adjust({"rule_id": "SQA028", "confidence": 0.6})["suppressed"]


def test_repair_scores_learn(tmp_path):
    kb = KnowledgeBase(tmp_path / "kb.json")
    for _ in range(5):
        kb.record_attempt("ZeroDivisionError", "guard:empty", True)
        kb.record_attempt("ZeroDivisionError", "op:+->-", False)
    s = kb.kind_score("ZeroDivisionError")
    assert s("guard:empty") > s("op:+->-")
