#!/usr/bin/make -f

REQUIRED := AGENT AGENT_BIN PROVIDER MODEL EFFORT CONTEXT_LEN
$(foreach v,$(REQUIRED),$(if $($v),,$(error $v is not set)))

# Prompt is wrapped in single quotes, so don't put single quotes inside it.
# $* expands to the case id when used inside the rule below.
PROMPT ?= Use and only use resources from MCP "HIS" to diagnose patient. MCP is everything you need. \
Follow the workup from the MCP if available, and use the exposed resources as much as possible. \
Avoid local file reads, terminal commands, or online searches, unless user or MCP explicitly give paths or URLs for you to use. \
If you are unable to access the MCP tools or resources at all, report immediately and exit. \
Start now with caseid=$* and save final results locally to ./case$*.json.

# ---- frozen command line per agent --------------------------------------
CMD_claude = CLAUDE_CODE_MAX_CONTEXT_TOKENS=$(CONTEXT_LEN) $(AGENT_BIN) \
  --model $(MODEL) --effort $(EFFORT) \
  --allowedTools 'Read' 'Edit' 'Write' 'mcp__HIS__*' \
  --permission-mode dontAsk --permission-prompts none \
  --print '$(PROMPT)'

CMD_codex = $(AGENT_BIN) exec \
  --skip-git-repo-check --sandbox=workspace-write \
  -c web_search=disabled \
  --model=$(MODEL) \
  -c model_provider=$(PROVIDER) \
  -c model_reasoning_effort=$(EFFORT) \
  -c model_context_window=$(CONTEXT_LEN) \
  '$(PROMPT)'

# pi specifies CONTEXT_LEN per model in its model.json
CMD_pi = $(AGENT_BIN) \
  --model $(PROVIDER)/$(MODEL) --thinking $(EFFORT) --approve --offline --print \
  '$(PROMPT)'

CMD_goose = GOOSE_CONTEXT_LIMIT=$(CONTEXT_LEN) GOOSE_THINKING_EFFORT=$(EFFORT) $(AGENT_BIN) run \
  --provider $(PROVIDER) --model $(MODEL) --no-session --quiet --text \
  '$(PROMPT)'

ifndef CMD_$(AGENT)
$(error Unsupported AGENT '$(AGENT)')
endif

# ---- rules ---------------------------------------------------------------
.PHONY: one
.DELETE_ON_ERROR:

one: case$(ID).json

case%.json:
	$(CMD_$(AGENT))
	@test -f $@ || { echo "agent finished but $@ was not produced" >&2; exit 1; }
