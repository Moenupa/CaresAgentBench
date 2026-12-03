def parse_effort(effort: str, agent: str) -> str:
    if agent == "pi":
        return {"none": "off"}.get(effort, effort)
    return effort
