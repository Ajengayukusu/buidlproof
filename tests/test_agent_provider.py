from buidlproof.agent import PORTAL_MODEL, select_provider


def test_no_key_means_no_provider():
    choice = select_provider({})
    assert choice.name == "none"
    assert choice.tool_loop is False


def test_openrouter_gets_the_tool_loop():
    choice = select_provider({"OPENROUTER_API_KEY": "sk-test"})
    assert choice.name == "openrouter"
    assert choice.tool_loop is True


def test_portal_is_no_tool_only():
    choice = select_provider({"CORTENSOR_API_KEY": "ct-test"})
    assert choice.name == "cortensor-portal"
    assert choice.model == PORTAL_MODEL == "oss-20b"
    assert choice.tool_loop is False


def test_openrouter_wins_over_portal_for_tools():
    choice = select_provider({"OPENROUTER_API_KEY": "sk-test", "CORTENSOR_API_KEY": "ct-test"})
    assert choice.name == "openrouter"
    assert choice.tool_loop is True
