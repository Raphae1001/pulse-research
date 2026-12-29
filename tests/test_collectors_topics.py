from pulse.collectors.topics import matched_topics


def test_matches_gold_and_fed_in_a_relevant_headline():
    topics = matched_topics("Gold prices rise as Fed signals rate cut")
    assert "gold" in topics
    assert "fed" in topics


def test_does_not_false_positive_on_similar_substrings():
    assert matched_topics("Confederate monument removed from city square") == []
    assert matched_topics("Extended warranty sales rise this quarter") == []


def test_matches_inflation_and_dollar():
    topics = matched_topics("US CPI data shows inflation cooling, dollar weakens")
    assert "inflation" in topics
    assert "dollar" in topics


def test_matches_geopolitics():
    assert "geopolitics" in matched_topics("Ceasefire talks collapse amid new conflict")


def test_matches_oil_and_opec():
    assert "oil" in matched_topics("OPEC agrees to cut crude output next quarter")


def test_matches_us_tech():
    assert "us_tech" in matched_topics("Nvidia leads Nasdaq tech stocks higher")


def test_no_match_on_unrelated_headline():
    assert matched_topics("Local bakery wins regional pastry award") == []
