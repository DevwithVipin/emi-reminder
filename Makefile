.PHONY: install run test evals evals-quick judge report latency

install:            ## install Python 3.12 deps with uv
	uv sync

run:                ## start the agent: open http://127.0.0.1:7860 in Chrome
	uv run lumen-agent

test:               ## unit + end-to-end tests (no network, no keys)
	uv run pytest -q

evals:              ## all scenarios, each its configured number of runs, with the judge
	uv run python -m evals.runner --judge

evals-quick:        ## one run of each scenario, no judge
	uv run python -m evals.runner --runs 1

judge:              ## judge a results folder: make judge RUN=evals/results/<id>
	uv run python -m evals.judge $(RUN)

report:             ## regenerate report.md: make report RUN=evals/results/<id>
	uv run python -m evals.report $(RUN)

latency:            ## voice-to-voice latency from call recordings
	uv run python -m lumen_agent.latency runs/recordings/*.wav
