from pathlib import Path
from typing import Literal

import typer

app = typer.Typer()


@app.command()
def time(jobids: list[int]):
    from .slurm import wall_time

    for jobid in jobids:
        n_jobs, time_s = wall_time(jobid=jobid)
        print(jobid, n_jobs, f"{time_s:.2f}sec")


@app.command()
def batch(
    end: int,
    *,
    tag: str = typer.Option("v0", envvar="TAG"),
    agents: list[Path] = [Path("codex")],  # noqa: B006
    provider: str = "openai",
    model: Literal[
        "DeepSeek-V4.1-Flash-1017",
        "gpt-6-luna",
        "gpt-6-sol",
        "claude-sonnet-5-5",
    ] = typer.Option("DeepSeek-V4.1-Flash-1017", envvar="MODEL"),
    effort: Literal["none", "low", "medium", "high", "xhigh", "max"] = typer.Option(
        "high", envvar="EFFORT"
    ),
    worker: int = typer.Option(1, envvar="WORKER"),
    exe: bool = False,
    args: str = "",
    context_len: int = 1_050_000,
):
    from .agentadapter import parse_effort
    from .cmd import run_cmd

    for agent in agents:
        workdir = Path(tag) / agent / f"{model}-{effort}"
        if workdir.exists() and any(workdir.iterdir()):
            raise typer.BadParameter(f"Exists: {workdir}")
        workdir.mkdir(parents=True, exist_ok=True)

        # a special bypass because codex reserves the 'openai' provider
        if provider == "openai" and agent.name == "codex":
            provider = "oopenai"

        run_cmd(
            [
                f"RUN={tag}-{effort}-{agent.name}",
                f"PROVIDER={provider}",
                f"MODEL={model}",
                f"EFFORT={parse_effort(effort, agent.name)}",
                f"CONTEXT_LEN={context_len}",
                "sbatch",
                f"{args}",
                f"--chdir {workdir}",
                f"--job-name {agent}",
                f"--array 0-{end - 1}%{worker}",
                "jobarr.sbatch",
            ],
            exe,
        )
