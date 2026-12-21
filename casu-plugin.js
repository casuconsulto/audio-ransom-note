/** vendored casu plug-in for ransom + ransom-preview: declares local facts only; casu declares policy/gates. generated 2026-12-20 from deploy-budget registry + repo listing (doctor debt batch); type is casu inference, correct it here if wrong. */
export default {
  "project": "ransom",
  "projects": [
    "ransom",
    "ransom-preview"
  ],
  "type": "service",
  "tier": "personal-canonical",
  "traits": [],
  "workpaths": [
    "doctor-core",
    "deploy-routes"
  ],
  "kb": [
    "deploy",
    "manifest",
    "vercel-exit"
  ],
  "doctorChecks": [
    "index",
    "docs",
    "tests",
    "plugin",
    "git-enrollment",
    "discord-git-logging"
  ],
  "locations": {
    "index": "index.md",
    "plugin": "casu-plugin.js",
    "readme": "README.md",
    "docs": "docs/",
    "tests": "tests/"
  },
  "hosts": {
    "ransom": {
      "canonical": "ransom.casuconsulto.click",
      "preview": "ransom.preview.casuconsulto.click"
    },
    "ransom-preview": {
      "canonical": "ransom.preview.casuconsulto.click",
      "preview": "ransom.preview.casuconsulto.click"
    }
  },
  "channels": [
    "service"
  ],
  "preview_mode": "manual",
  "rollback": "casu deploy rollback <project> preview (previous known-good, new token); canonical: switch back / previous bundle (casu kb rollback)"
};
