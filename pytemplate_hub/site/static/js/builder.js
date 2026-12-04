// A pack page's command builder: a version, a project name, a profile, and three commands (create,
// preview, and the fully pinned form for CI). It sets text, data attributes, and hidden or disabled
// states only; it never builds HTML. The address keeps the choice (?profile=…&name=…&version=…),
// which "Copy link" copies. With the builder running, the per-profile command blocks the page holds
// for readers without scripts are hidden, so each command appears once.

const $ = (id) => document.getElementById(id);
const builder = document.querySelector("[data-builder]");
const NAME = /^[a-z][a-z0-9-]*[a-z0-9]$|^[a-z]$/;

if (builder) {
  const { pack, tag: latest, source } = builder.dataset;
  const versionSelect = $("b-version");
  const versions = versionSelect
    ? [...versionSelect.options].map((option) => ({
      tag: option.value,
      commit: option.dataset.commit,
      digest: option.dataset.digest,
      profiles: option.dataset.profiles.split(" ").filter(Boolean),
    }))
    : [{ tag: latest, commit: builder.dataset.commit, digest: builder.dataset.digest, profiles: null }];
  const profileOptions = [...$("b-profile").options];
  const tabs = [...builder.querySelectorAll("[data-tab]")];
  const picks = [...document.querySelectorAll("[data-profile-pick]")];
  const details = [...document.querySelectorAll("[data-profile-detail]")];
  const profiles = profileOptions.map((option) => option.value);
  const tabNames = tabs.map((tab) => tab.dataset.tab);
  const state = { tab: "create", name: "my-project", profile: profiles[0], yes: true, version: latest };
  let dirty = Boolean(location.search);

  const params = new URLSearchParams(location.search);
  if (profiles.includes(params.get("profile"))) state.profile = params.get("profile");
  if (NAME.test(params.get("name") || "")) state.name = params.get("name");
  if (tabNames.includes(params.get("tab"))) state.tab = params.get("tab");
  if (params.get("yes") === "0") state.yes = false;
  if (versions.some((version) => version.tag === params.get("version"))) state.version = params.get("version");

  for (const block of document.querySelectorAll("[data-no-builder]")) block.hidden = true;

  const current = () => versions.find((version) => version.tag === state.version) || versions[0];
  const offered = (version) => version.profiles || profiles;

  function command() {
    const { tag, commit, digest } = current();
    if (state.tab === "plan") return `uvx pytemplate-uv@latest plan --name ${state.name} -h ${pack}@${tag} -p ${state.profile}`;
    if (state.tab === "pinned") {
      return `uvx pytemplate-uv@latest create ${state.name} -p ${state.profile} --template ${source} `
        + `--template-ref ${tag} --template-commit ${commit} --template-digest ${digest} -y`;
    }
    return `uvx pytemplate-uv@latest create ${state.name} -h ${pack}@${tag} -p ${state.profile}${state.yes ? " -y" : ""}`;
  }

  function multiline(cmd) {
    return cmd.replace(/ (--template |--template-commit |--template-digest )/g, " \\\n  $1");
  }

  const NOTES = {
    create: (tag) => `pytemplate-uv 3.5 or later reads the commit and digest the hub checked for ${tag}, refuses the pack if anything changed, and writes nothing.`,
    plan: "plan lists the files and the dependencies the project would get. It writes nothing.",
    pinned: "The commit and digest are in the command itself, so it never reads the hub's index: for CI and machines without network access.",
  };

  function update() {
    const version = current();
    const available = offered(version);
    if (!available.includes(state.profile)) state.profile = available[0];
    for (const option of profileOptions) option.disabled = !available.includes(option.value);
    if (versionSelect) versionSelect.value = version.tag;
    const valid = NAME.test(state.name);
    const help = $("b-name-help");
    $("b-name").setAttribute("aria-invalid", String(!valid));
    help.className = valid ? "" : "err";
    help.textContent = valid ? "A lowercase name, for example market-data-api." : "Use lowercase letters, digits, and hyphens, starting with a letter.";
    const text = command();
    $("b-cmd").textContent = multiline(text);
    $("b-copy").dataset.copy = text;
    $("b-copy").disabled = !valid;
    const note = NOTES[state.tab];
    $("b-note").textContent = typeof note === "function" ? note(version.tag) : note;
    $("b-yes-row").hidden = state.tab !== "create";
    $("b-yes").checked = state.yes;
    for (const tab of tabs) tab.setAttribute("aria-selected", String(tab.dataset.tab === state.tab));
    for (const pick of picks) pick.checked = pick.value === state.profile;
    for (const detail of details) detail.hidden = detail.dataset.profileDetail !== state.profile;
    $("b-profile").value = state.profile;
    const query = new URLSearchParams({ profile: state.profile, name: state.name });
    if (state.tab !== "create") query.set("tab", state.tab);
    if (!state.yes) query.set("yes", "0");
    if (version.tag !== latest) query.set("version", version.tag);
    const shareUrl = `${location.href.split("?")[0].split("#")[0]}?${query}`;
    if (dirty) history.replaceState(null, "", `?${query}`);
    $("b-link").dataset.copy = shareUrl;
  }

  $("b-name").value = state.name;
  $("b-name").addEventListener("input", (event) => { dirty = true; state.name = event.target.value.trim(); update(); });
  $("b-profile").addEventListener("change", (event) => { dirty = true; state.profile = event.target.value; update(); });
  if (versionSelect) versionSelect.addEventListener("change", (event) => { dirty = true; state.version = event.target.value; update(); });
  $("b-yes").addEventListener("change", (event) => { dirty = true; state.yes = event.target.checked; update(); });
  for (const tab of tabs) tab.addEventListener("click", () => { dirty = true; state.tab = tab.dataset.tab; update(); });
  for (const pick of picks) pick.addEventListener("change", () => { dirty = true; state.profile = pick.value; update(); });
  update();
}
