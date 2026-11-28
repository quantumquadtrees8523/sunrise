# Agent notes

Sunrise is the skillset: the skills and the tools they use, vendor-neutral, for any Home Assistant user and
any agent. It makes no internet calls (`tests/test_local_only.py`); anything that talks to the internet
belongs in Console (`quantumquadtrees8523/console-integration`).

## How you work

- **Every build job starts with tickets** (owner, 2026-11-28). A Linear issue in the Console Home team (`CON`)
  carries the product story; a GitHub issue in each repo the job touches carries the engineering record. Open
  both before writing code, or pick up existing ones. Put the Linear ID (`CON-123`) in the branch name and the PR
  title so Linear links the PR, and link the Linear issue from the GitHub issue. One build chat per Linear issue.
- One GitHub Issue, one branch, one PR. CI is the gate. A behavior is done only when a test proves it.
- Console counts how often each Sunrise tool and skill is used. A new tool or skill also needs an entry in
  Console's usage registry (`custom_components/console/metrics.py` in console-integration, from CON-34 on), or
  Console's tests fail.
