# PH Steels repository instructions

## GitHub sync

Sync completed source changes to the private GitHub repository `Thatweirdguy1/ph-steel-stock` as part of each task unless the owner asks for local-only work. Verify the destination and its private visibility, fetch the target branch, run relevant checks, and review the staged diff before pushing. Verify the remote ref after the push. Respect branch protection and review requirements. If a push is blocked or would overwrite remote work, stop and report the blocker.

Stage only the files intended for the task. Keep live stock data, source workbooks, exports, backups, internal handoff and exception notes, session data, and tool caches local. Never commit passwords, API keys, tokens, private keys, environment files, or credential material. Use the existing Git credential manager or approved GitHub connection. Follow [GitHub's secret handling guidance](https://docs.github.com/en/get-started/learning-to-code/storing-your-secrets-safely) and never bypass push protection.
