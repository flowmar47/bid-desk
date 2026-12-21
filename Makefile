.PHONY: sync demo test eval record lint typecheck check report analysis

sync:
	uv sync --frozen

demo:
	uv run bidesk demo

test:
	uv run pytest

eval:
	uv run bidesk eval $(if $(GATE),--gate,)

record:
	uv run bidesk record --config $(CONFIG)

report:
	uv run bidesk report
analysis:
	uv run python -m bidesk.evals.posttest

lint:
	uv run ruff check src tests synth evals
	uv run ruff format --check src tests synth evals

typecheck:
	uv run mypy

check: lint typecheck test
	uv run bidesk eval --check --gate
	uv run bidesk report --check
	uv run python -m bidesk.evals.posttest --check
