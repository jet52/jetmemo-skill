SKILL_NAME := jetmemo
VERSION := $(shell cat VERSION)
ZIP_NAME := $(SKILL_NAME)-skill-v$(VERSION).zip
PLUGIN_ZIP := $(SKILL_NAME)-plugin-v$(VERSION).zip
JETCITE_SRC := ../jetcite/src/jetcite
JETCITE_DEST := skill/lib/jetcite
SPLITMARKS_SRC := ../splitmarks/splitmarks.py
SPLITMARKS_DEST := skill/scripts/splitmarks.py
TEXTQUALITY_SRC := ../splitmarks/textquality.py
TEXTQUALITY_DEST := skill/scripts/textquality.py
CITESTYLE_SRC := ../jetcite/reference/nd-citation-style.md
CITESTYLE_DEST := skill/references/nd-citation-style.md
CHECKMODEL_SRC := ../jetredline/skills/jetredline/check_model.py
CHECKMODEL_DEST := skill/scripts/check_model.py
BOOTSTRAP_SRC := ../jetredline/skills/jetredline/bootstrap_env.py
BOOTSTRAP_DEST := skill/bootstrap_env.py
READINGORDER_SRC := ../jetredline/skills/jetredline/reading_order.py
READINGORDER_DEST := skill/scripts/reading_order.py
# The interpreter for the tests. uv supplies the skill's own requirements plus
# pytest and PyMuPDF in a throwaway environment, so nothing is installed
# system-wide; without uv, python3 must already have them.
TEST_PY := $(if $(shell command -v uv 2>/dev/null),uv run --quiet --no-project --with-requirements skill/requirements.txt --with pytest --with pymupdf python,python3)

.PHONY: package package-plugin package-all clean install test test-unit release check-assets vendor-jetcite vendor-splitmarks vendor-textquality vendor-citestyle vendor-checkmodel vendor-bootstrap vendor-readingorder drift-check version-check
.PHONY: build-skill build-plugin

# Public targets clean first, then delegate. package-all cleans once so the
# two build recipes cannot clobber each other's output.
#
# The clean matters: `zip -r` ADDS to an existing archive rather than replacing
# it, so building over a stale zip keeps every file any earlier build put
# there. jetbriefcheck shipped exactly that bug — its archive had quietly
# accumulated repo-root files that were never part of the skill.
package: clean build-skill
package-plugin: clean build-plugin
package-all: clean build-skill build-plugin

# Standalone installer bundle: jetmemo-skill/ at the archive root, carrying the
# skill tree plus install.py/install.sh for a manual drop into ~/.claude/skills/.
build-skill:
	mkdir -p $(SKILL_NAME)-skill
	cp -r skill/ install.py install.sh README.md VERSION $(SKILL_NAME)-skill/
	cd $(SKILL_NAME)-skill && rm -rf .venv node_modules package-lock.json __pycache__ TODO.md
	find $(SKILL_NAME)-skill -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	zip -r $(ZIP_NAME) $(SKILL_NAME)-skill/
	rm -rf $(SKILL_NAME)-skill

# Plugin archive for Cowork ("Customize -> Plugins") and marketplace upload.
#
# Shape is dictated by the manifest, not by taste: plugin.json declares
# "skills": "./skill", so the archive must carry .claude-plugin/plugin.json at
# its root and the skill tree at exactly that relative path. The installer
# bundle above is NOT interchangeable — it nests everything under
# jetmemo-skill/ and ships no manifest, so Cowork reads it as a bare skill.
build-plugin:
	zip -r $(PLUGIN_ZIP) .claude-plugin/plugin.json skill/ \
		-x "skill/.venv/*" "skill/node_modules/*" \
		   "skill/package-lock.json" "*/__pycache__/*" "*.pyc"

# The version lives in three places that must agree: VERSION (canonical, drives
# the zip name and the release tag), the plugin manifest, and the SKILL.md
# frontmatter the model reads. v3.9.0 and v3.10.0 both shipped with only VERSION
# bumped, leaving the other two at 3.8.5; this makes that failure loud.
version-check:
	@V=$$(cat VERSION) && \
	PV=$$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' .claude-plugin/plugin.json | head -1) && \
	SV=$$(sed -n 's/^version:[[:space:]]*//p' skill/SKILL.md | head -1) && \
	if [ "$$V" != "$$PV" ] || [ "$$V" != "$$SV" ]; then \
	  echo "VERSION DRIFT: VERSION=$$V plugin.json=$$PV SKILL.md=$$SV"; exit 1; \
	fi; \
	echo "version: $$V consistent across VERSION, plugin.json, SKILL.md."

# The tag push triggers .github/workflows/release.yml, which creates the
# release and attaches both zips (stamping the version and date into SKILL.md
# first). That workflow is the ONLY thing that creates the release. This
# target used to run `gh release create` too, and the two raced (jetredline
# v4.37.0: the local create collided with the workflow's assets and make
# exited with an error after a good release). Now: tag, push, wait for the
# tag's workflow run, then verify the assets (check-assets re-uploads any
# missing zip from this local build). package-all still runs first, so a
# broken build fails before anything is tagged.
#
# Do not "make -n release" to preview this: the recipe calls $(MAKE), and
# make runs any such line even under -n, so it really tags and pushes.
release: version-check package-all
	@VERSION=$$(cat VERSION) && TAG="v$$VERSION" && \
	git tag -a "$$TAG" -m "Release $$TAG" && \
	git push origin main && \
	git push origin "$$TAG" && \
	echo "Waiting for the Release workflow to publish $$TAG ..." && \
	RUN="" && for i in $$(seq 1 30); do \
	  RUN=$$(gh run list --workflow release.yml --branch "$$TAG" --event push \
	         --limit 1 --json databaseId --jq '.[0].databaseId // empty'); \
	  [ -n "$$RUN" ] && break; sleep 4; \
	done && \
	{ [ -n "$$RUN" ] || { echo "FAIL: no Release workflow run started for $$TAG"; exit 1; }; } && \
	gh run watch "$$RUN" --exit-status >/dev/null && \
	$(MAKE) --no-print-directory check-assets TAG="$$TAG" ASSETS="$(PLUGIN_ZIP) $(ZIP_NAME)" && \
	echo "Released $$TAG"

# `gh release create` has been observed to exit 0 after silently skipping an
# asset: jetredline v4.19.1 was handed three zips, attached two, and reported
# success, so `make release` announced a release that was missing the file
# manual installers download. Nothing in the toolchain caught it. This asserts
# every expected asset actually landed, retries once, then fails hard — a
# release that cannot prove its assets is a failed release.
check-assets:
	@test -n "$(TAG)" || { echo "check-assets: TAG not set"; exit 1; }
	@for f in $(ASSETS); do \
	  if ! gh release view "$(TAG)" --json assets --jq '.assets[].name' | grep -qx "$$f"; then \
	    echo "MISSING: $$f did not attach to $(TAG); retrying upload"; \
	    gh release upload "$(TAG)" "$$f" --clobber || true; \
	  fi; \
	done
	@missing=0; \
	for f in $(ASSETS); do \
	  gh release view "$(TAG)" --json assets --jq '.assets[].name' | grep -qx "$$f" || \
	    { echo "FAIL: $$f is still not attached to $(TAG)"; missing=1; }; \
	done; \
	[ $$missing -eq 0 ] || exit 1; \
	echo "assets verified on $(TAG): $(ASSETS)"

vendor-jetcite:
	@test -d $(JETCITE_SRC) || (echo "FAIL: jetcite source not found at $(JETCITE_SRC)" && exit 1)
	rm -rf $(JETCITE_DEST)
	cp -r $(JETCITE_SRC) $(JETCITE_DEST)
	find $(JETCITE_DEST) -type d -name __pycache__ -exec rm -rf {} +  2>/dev/null || true
	@echo "Vendored jetcite from $(JETCITE_SRC)"

# Depends on vendor-textquality because splitmarks imports textquality inside a
# try/except: vendoring the script without the module leaves --check-text
# silently back on the old density-only behaviour, which is the exact failure
# this pairing exists to prevent. The two always move together.
vendor-splitmarks: vendor-textquality
	@test -f $(SPLITMARKS_SRC) || (echo "FAIL: splitmarks source not found at $(SPLITMARKS_SRC)" && exit 1)
	cp $(SPLITMARKS_SRC) $(SPLITMARKS_DEST)
	@echo "Vendored splitmarks from $(SPLITMARKS_SRC)"

# Text-layer quality scorer that splitmarks --check-text consults to tell a
# corrupt text layer (dense but garbage) from a missing one. Canonical copy
# lives in the splitmarks repo beside the script that imports it; it must land
# in the same directory as splitmarks.py for that import to resolve.
vendor-textquality:
	@test -f $(TEXTQUALITY_SRC) || (echo "FAIL: textquality source not found at $(TEXTQUALITY_SRC)" && exit 1)
	cp $(TEXTQUALITY_SRC) $(TEXTQUALITY_DEST)
	@echo "Vendored textquality from $(TEXTQUALITY_SRC)"

# The ND Supreme Court's Redbook supplement. Canonical copy lives in the jetcite
# repo so jetmemo, jetredline, and jetrehearing cite one identical rule set.
vendor-citestyle:
	@test -f $(CITESTYLE_SRC) || (echo "FAIL: citation-style source not found at $(CITESTYLE_SRC)" && exit 1)
	cp $(CITESTYLE_SRC) $(CITESTYLE_DEST)
	@echo "Vendored nd-citation-style.md from $(CITESTYLE_SRC)"

# The Opus-class model gate. Canonical copy lives in jetredline; every string
# in it is skill-agnostic so the copies stay byte-identical, which is what lets
# jetredline's test suite stand as this one's coverage too.
vendor-bootstrap:
	@test -f $(BOOTSTRAP_SRC) || (echo "FAIL: bootstrap_env source not found at $(BOOTSTRAP_SRC)" && exit 1)
	cp $(BOOTSTRAP_SRC) $(BOOTSTRAP_DEST)
	@echo "Vendored bootstrap_env.py from $(BOOTSTRAP_SRC)"

vendor-checkmodel:
	@test -f $(CHECKMODEL_SRC) || (echo "FAIL: check_model source not found at $(CHECKMODEL_SRC)" && exit 1)
	cp $(CHECKMODEL_SRC) $(CHECKMODEL_DEST)
	@echo "Vendored check_model.py from $(CHECKMODEL_SRC)"

# Per-page reading order for pdftotext. Canonical copy lives in jetredline;
# extract_text.py imports it from beside itself, and jetchron vendors both.
# Without it, scanned-transcript pages extract with their words scrambled.
vendor-readingorder:
	@test -f $(READINGORDER_SRC) || (echo "FAIL: reading_order source not found at $(READINGORDER_SRC)" && exit 1)
	cp $(READINGORDER_SRC) $(READINGORDER_DEST)
	@echo "Vendored reading_order.py from $(READINGORDER_SRC)"

# Fail if a vendored copy has drifted from its canonical source repo.
# Tolerant of canonical being absent (e.g. on an install-only machine).
drift-check:
	@if [ -d $(JETCITE_SRC) ]; then \
	  diff -rq -x __pycache__ $(JETCITE_SRC) $(JETCITE_DEST) >/dev/null || { echo "DRIFT: $(JETCITE_DEST) differs from canonical $(JETCITE_SRC) — run 'make vendor-jetcite'"; exit 1; }; \
	  echo "jetcite: in sync with canonical."; \
	else \
	  echo "jetcite: canonical repo not present ($(JETCITE_SRC)); skipping drift check."; \
	fi
	@if [ -f $(SPLITMARKS_SRC) ]; then \
	  cmp -s $(SPLITMARKS_SRC) $(SPLITMARKS_DEST) || { echo "DRIFT: $(SPLITMARKS_DEST) differs from canonical $(SPLITMARKS_SRC) — run 'make vendor-splitmarks'"; exit 1; }; \
	  echo "splitmarks: in sync with canonical."; \
	else \
	  echo "splitmarks: canonical repo not present ($(SPLITMARKS_SRC)); skipping drift check."; \
	fi
	@if [ -f $(TEXTQUALITY_SRC) ]; then \
	  cmp -s $(TEXTQUALITY_SRC) $(TEXTQUALITY_DEST) || { echo "DRIFT: $(TEXTQUALITY_DEST) differs from canonical $(TEXTQUALITY_SRC) — run 'make vendor-textquality'"; exit 1; }; \
	  echo "textquality: in sync with canonical."; \
	else \
	  echo "textquality: canonical repo not present ($(TEXTQUALITY_SRC)); skipping drift check."; \
	fi
	@if [ -f $(CITESTYLE_SRC) ]; then \
	  cmp -s $(CITESTYLE_SRC) $(CITESTYLE_DEST) || { echo "DRIFT: $(CITESTYLE_DEST) differs from canonical $(CITESTYLE_SRC) — run 'make vendor-citestyle'"; exit 1; }; \
	  echo "nd-citation-style: in sync with canonical."; \
	else \
	  echo "nd-citation-style: canonical repo not present ($(CITESTYLE_SRC)); skipping drift check."; \
	fi
	@if [ -f $(CHECKMODEL_SRC) ]; then \
	  cmp -s $(CHECKMODEL_SRC) $(CHECKMODEL_DEST) || { echo "DRIFT: $(CHECKMODEL_DEST) differs from canonical $(CHECKMODEL_SRC) — run 'make vendor-checkmodel'"; exit 1; }; \
	  echo "check_model: in sync with canonical."; \
	else \
	  echo "check_model: canonical repo not present ($(CHECKMODEL_SRC)); skipping drift check."; \
	fi
	@if [ -f $(BOOTSTRAP_SRC) ]; then \
	  cmp -s $(BOOTSTRAP_SRC) $(BOOTSTRAP_DEST) || { echo "DRIFT: $(BOOTSTRAP_DEST) differs from canonical $(BOOTSTRAP_SRC) — run 'make vendor-bootstrap'"; exit 1; }; \
	  echo "bootstrap_env: in sync with canonical."; \
	else \
	  echo "bootstrap_env: canonical repo not present ($(BOOTSTRAP_SRC)); skipping drift check."; \
	fi
	@if [ -f $(READINGORDER_SRC) ]; then \
	  cmp -s $(READINGORDER_SRC) $(READINGORDER_DEST) || { echo "DRIFT: $(READINGORDER_DEST) differs from canonical $(READINGORDER_SRC) — run 'make vendor-readingorder'"; exit 1; }; \
	  echo "reading_order: in sync with canonical."; \
	else \
	  echo "reading_order: canonical repo not present ($(READINGORDER_SRC)); skipping drift check."; \
	fi

clean:
	rm -f $(SKILL_NAME)-skill*.zip $(SKILL_NAME)-plugin*.zip
	rm -rf $(SKILL_NAME)-skill

install:
	python3 install.py

test: drift-check version-check test-unit
	@echo "Validating skill structure..."
	@test -f skill/SKILL.md || (echo "FAIL: skill/SKILL.md missing" && exit 1)
	@test -d skill/references || (echo "FAIL: skill/references/ missing" && exit 1)
	@test -d skill/scripts || (echo "FAIL: skill/scripts/ missing" && exit 1)
	@test -f skill/scripts/splitmarks.py || (echo "FAIL: skill/scripts/splitmarks.py missing" && exit 1)
	@test -f skill/scripts/textquality.py || (echo "FAIL: skill/scripts/textquality.py missing — run 'make vendor-textquality'" && exit 1)
	@test -f skill/scripts/check_model.py || (echo "FAIL: skill/scripts/check_model.py missing — run 'make vendor-checkmodel'" && exit 1)
	@test -f skill/scripts/reading_order.py || (echo "FAIL: skill/scripts/reading_order.py missing — run 'make vendor-readingorder'" && exit 1)
	@test -d skill/lib/jetcite || (echo "FAIL: skill/lib/jetcite/ missing — run 'make vendor-jetcite'" && exit 1)
	@test -f install.py || (echo "FAIL: install.py missing" && exit 1)
	@test -f README.md || (echo "FAIL: README.md missing" && exit 1)
	@test -f VERSION || (echo "FAIL: VERSION missing" && exit 1)
	@if [ -f test-data/check_page_break_pipeline.py ]; then \
	  $(TEST_PY) -W ignore::FutureWarning test-data/check_page_break_pipeline.py; \
	else \
	  echo "SKIP: page-break pipeline check (test-data/ not present)"; \
	fi
	@echo "All checks passed."

test-unit:
	@echo "Running unit tests..."
	$(TEST_PY) -m pytest tests/ -q
