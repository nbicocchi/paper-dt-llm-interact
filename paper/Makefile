LATEXMK ?= latexmk
MAIN := main.tex
BUILD_DIR := build

.DEFAULT_GOAL := all
.PHONY: all build data clean help

# latexmk handles LaTeX passes, BibTeX and cross-reference resolution.
all: build

build:
	$(LATEXMK) -pdf -interaction=nonstopmode -halt-on-error -file-line-error -emulate-aux-dir -auxdir="$(BUILD_DIR)" -outdir=. "$(MAIN)"
	@printf 'PDF: main.pdf\n'

data:
	python3 scripts/summarize_campaign.py

# Remove auxiliary files, preserving the compiled PDF.
clean:
	$(LATEXMK) -c -emulate-aux-dir -auxdir="$(BUILD_DIR)" -outdir=. "$(MAIN)"

help:
	@printf '%s\n' \
		'make        Build the paper, including bibliography and references.' \
		'make build  Same as make.' \
		'make data   Regenerate campaign tables and plots from archived scores.' \
		'make clean  Remove auxiliary files; preserve the PDF.' \
		'Output:     main.pdf (auxiliary files in build/)' \
		'Requires:   make, latexmk, pdflatex, BibTeX and the packages in main.tex.'
