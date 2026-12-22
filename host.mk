# Additional build goal for a separate, offline host tool. No changes to the image.
ADMIN_DIR := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
$(eval $(call RUST_PROGRAM,spam-trust,$(ADMIN_DIR)trust.rs,$(SPAM_RLIB),$(SLOPCRYPTO_LIB)))
# Rust stores the source path for panic locations. Use a stable label for
# new builds. For comparison with an old kit, override only that label.
TRUST_SOURCE_LABEL ?= spam-tools/trust.rs
$(BIN)/spam-trust: private RUSTFLAGS += --remap-path-prefix=$(ADMIN_DIR)trust.rs=$(TRUST_SOURCE_LABEL)
.PHONY: admin-tools
admin-tools: $(BUILD)/.audit-spam $(BUILD)/.audit-spam-trust
