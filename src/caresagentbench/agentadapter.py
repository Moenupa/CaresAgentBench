def parse_effort(effort: str, agent: str) -> str:
    if agent == "pi":
        return {"none": "off"}.get(effort, effort)
    return effort


def parse_provider(provider: str, agent: str) -> str:
    # a special bypass because codex reserves the 'openai' provider
    if agent == "codex":
        return {"openai": "oopenai"}.get(provider, provider)
    return provider
