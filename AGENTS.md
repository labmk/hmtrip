# hmtrip: for a coding agent

- Read `README.md`, then what `docs/development.md` says about building and testing.
- The rules every HM app follows (design, contract, build, deploy) are in https://github.com/labmk/hmkit:
  its `README.md` says which file answers what. Read only the part the task needs.
- One task is one branch and one pull request. Never push to `main`. Merge on green checks only.
- Every change moves `VERSION` one position (x.yy.z: technology, feature, fix) and adds a line to `CHANGELOG.md`.
- Update the docs in the same change. They say what is true now.
- Invented data only: no real person, address, token or key in code, tests, pictures or docs.
- Plans, notes and local settings do not go into the repository. State lives in GitHub issues.
- Check the licence before adding third-party code, a font, a picture or a model, and name it in the pull request.
