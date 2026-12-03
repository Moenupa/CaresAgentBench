import re


def elapsed_seconds(value: str) -> float:
    """Convert Slurm's [D-]HH:MM:SS elapsed time to seconds."""
    days = 0
    if "-" in value:
        day_str, value = value.split("-", 1)
        days = int(day_str)

    hours, minutes, seconds = map(float, value.split(":"))
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def wall_time(jobid: int) -> tuple[int, float]:
    import subprocess

    result = subprocess.run(
        ["sacct", "-X", "-S", "now-60days", "-j", str(jobid)],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    lines = result.stdout.splitlines()
    if len(lines) < 2:
        raise ValueError("Expected a sacct header and separator line")

    columns = lines[0].split()
    if "Elapsed" not in columns:
        raise ValueError("The sacct output does not contain an Elapsed column")

    # Use the dashed separator to locate fixed-width columns.
    # Unlike splitting each row, this handles JobName values with spaces.
    spans = list(re.finditer(r"-+", lines[1]))
    if len(spans) != len(columns):
        raise ValueError("Unexpected sacct column layout")

    elapsed_span = spans[columns.index("Elapsed")]
    elapsed_time = [
        elapsed_seconds(line[elapsed_span.start() : elapsed_span.end()].strip())
        for line in lines[2:]
        if line.strip()
    ]
    avg = sum(elapsed_time) / len(elapsed_time) if elapsed_time else 0
    return len(elapsed_time), avg
