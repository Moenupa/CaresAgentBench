#!/bin/sh
#SBATCH -o ../logs/%x/%A/%a.out
#SBATCH -e ../logs/%x/%A/%a.err
#SBATCH -t 1-00:00:00
#SBATCH --nodes=1
#SBATCH --ntasks-per-node=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH -J codex
#SBATCH --array=0-0

set -e
set -x

# fallback, core params to be defined outside
export RUN="${RUN:-debug}"
export PROVIDER="${PROVIDER:-openrouter}"
export MODEL="${MODEL:-DeepSeek-V4.1-Flash-1017}"
export EFFORT="${EFFORT:-high}"

# auto find agent path and agent name
export AGENT_BIN="${AGENT_BIN:-$SLURM_JOB_NAME}"
export AGENT="${AGENT:-$(basename -- "$AGENT_BIN")}"

# for tracking
export LANGFUSE_TRACING_ENVIRONMENT=$RUN
export LANGFUSE_ENVIRONMENT=$RUN
export OTEL_SERVICE_NAME=$RUN
export OTEL_RESOURCE_ATTRIBUTES="deployment.environment=$RUN"

make -f ../../../Run.Makefile one ID="$SLURM_ARRAY_TASK_ID"
