SHELL := /bin/sh
SPAM ?= $(CURDIR)/build/spam
HELLO ?= $(CURDIR)/build/slophello
# The commit of a release of SPAM: v0.2.0.
SPAM_REV := 8c245398f1661d32ab8e74d7b5045f6c18277ab3
HELLO_REV := 7b0452b17a1e700b51c1c551fdcfe98d981ee053
PYTHON ?= python3
SPAM_MAKE = $(MAKE) -C "$(abspath $(SPAM))" -f Makefile -f "$(CURDIR)/host.mk"

.PHONY: all deps check-spam check-hello check check-ssh check-kit
all: check-spam
	+$(SPAM_MAKE) admin-tools
	install -m 755 "$(abspath $(SPAM))/build/bin/spam" "$(abspath $(SPAM))/build/bin/spam-trust" .

# This is the only target that needs network access. SPAM's own Makefile fetches the SDK and the
# library that SPAM pins, and compares their SHA-256.
deps:
	@mkdir -p build
	@set -eu; fetch() { \
		if [ ! -e "$$1" ]; then \
			git init -q "$$1"; \
			git -C "$$1" fetch -q --no-tags --depth=1 "https://github.com/Slopinux/$$2.git" "$$3"; \
			git -C "$$1" checkout -q --detach "$$3"; \
		fi; \
	}; fetch "$(SPAM)" spam "$(SPAM_REV)"; fetch "$(HELLO)" slophello "$(HELLO_REV)"
	@$(MAKE) --no-print-directory check-spam check-hello
	+@$(MAKE) --no-print-directory -C "$(abspath $(SPAM))" sdk/component.mk

check-spam:
	@test "$$(git -C "$(SPAM)" rev-parse HEAD)" = "$(SPAM_REV)" || { echo "Expected spam $(SPAM_REV); run make deps in a fresh checkout" >&2; exit 1; }
	@git -C "$(SPAM)" diff --quiet HEAD -- || { echo "Modified spam checkout" >&2; exit 1; }

check-hello:
	@test "$$(git -C "$(HELLO)" rev-parse HEAD)" = "$(HELLO_REV)" || { echo "Expected slophello $(HELLO_REV); run make deps in a fresh checkout" >&2; exit 1; }
	@git -C "$(HELLO)" diff --quiet HEAD -- || { echo "Modified slophello checkout" >&2; exit 1; }

check: all check-hello
	+$(SPAM_MAKE) "$(abspath $(SPAM))/build/.audit-slophello"
	$(PYTHON) -B test_admin.py "$(abspath $(SPAM))" "$(abspath $(HELLO))"

check-ssh: all
	$(PYTHON) -B test_ssh.py

check-kit: all
	@test -n "$(KIT)" || { echo "Set KIT to an extracted toolkit directory" >&2; exit 1; }
	$(PYTHON) -IB check_kit.py "$(KIT)"
