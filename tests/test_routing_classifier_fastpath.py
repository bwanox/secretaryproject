from app.gui.routing import classifier


def test_classify_intent_fastpath_works_without_ollama(monkeypatch) -> None:
    class _ShouldNotConstruct:
        def __init__(self, *args, **kwargs) -> None:
            raise AssertionError("Ollama router should not be constructed for high-confidence fast-path prompts")

    monkeypatch.setattr(classifier, "OllamaClient", _ShouldNotConstruct)

    result = classifier.classify_intent("what time is it right now?")

    assert result["intent"] == "reasoning"
    assert float(result.get("confidence", 0.0)) >= 0.75
