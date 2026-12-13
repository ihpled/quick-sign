SHELL := /bin/bash

.PHONY: srpm

outdir ?= $(CURDIR)/dist
SPEC := packaging/rpm/quick-sign.spec

srpm:
	@set -euo pipefail; \
	git config --global --add safe.directory "$(CURDIR)" 2>/dev/null || true; \
	NAME="$$(awk '/^Name:/ {print $$2; exit}' "$(SPEC)")"; \
	VERSION="$$(awk '/^Version:/ {print $$2; exit}' "$(SPEC)")"; \
	TOPDIR="$$(mktemp -d)"; \
	trap 'rm -rf "$$TOPDIR"' EXIT; \
	mkdir -p "$$TOPDIR"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} "$(outdir)"; \
	git archive --format=tar.gz --prefix="$${NAME}-$${VERSION}/" HEAD \
	  -o "$$TOPDIR/SOURCES/$${NAME}-$${VERSION}.tar.gz"; \
	cp "$(SPEC)" "$$TOPDIR/SPECS/"; \
	rpmbuild -bs --define "_topdir $$TOPDIR" "$$TOPDIR/SPECS/$$(basename "$(SPEC)")"; \
	cp "$$TOPDIR"/SRPMS/*.src.rpm "$(outdir)/"; \
	ls -lh "$(outdir)"/*.src.rpm
