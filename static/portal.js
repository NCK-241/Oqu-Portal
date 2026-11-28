const feedback = document.getElementById("page-feedback");
const csrf = document.querySelector('meta[name="csrf-token"]').content;
const idFields = new Set(["subject_id", "group_id", "recipient_id"]);

function showMessage(message, error = true) {
  feedback.textContent = message;
  feedback.classList.toggle("success", !error);
  feedback.hidden = false;
  feedback.scrollIntoView({ block: "nearest" });
}

function errorMessage(result) {
  if (typeof result?.detail === "string") return result.detail;
  if (Array.isArray(result?.detail)) {
    const fields = {
      title: "Тақырып", description: "Мәтін", subject_id: "Пән", full_name: "Аты-жөні",
      email: "Электрондық пошта", password: "Құпиясөз", note: "Себебі",
    };
    const names = [...new Set(result.detail.map(item => fields[item.loc.at(-1)]).filter(Boolean))];
    if (names.length) return `Мына өрістерді тексеріңіз: ${names.join(", ")}.`;
  }
  return "Енгізілген деректерді тексеріп, әрекетті қайталаңыз.";
}

function makeBody(form) {
  const data = new FormData(form);
  if (form.dataset.format === "multipart") return { body: data };
  if (form.dataset.format === "urlencoded") return { body: new URLSearchParams(data) };
  if (form.dataset.method === "DELETE" || ![...data].length) return {};
  const files = data.getAll("files").filter(file => file.name);
  data.delete("files");
  const payload = Object.fromEntries(data);
  for (const name of Object.keys(payload)) {
    if (idFields.has(name)) payload[name] = payload[name] ? Number(payload[name]) : null;
  }
  if (form.dataset.format === "publication") {
    const body = new FormData();
    body.set("publication", JSON.stringify(payload));
    for (const file of files) body.append("files", file);
    return { body };
  }
  return { body: JSON.stringify(payload), contentType: "application/json" };
}

const editor = document.querySelector('form[data-success]');
let editorDirty = false;
editor?.addEventListener("input", () => { editorDirty = true; });

for (const form of document.querySelectorAll("form[data-api]")) {
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (form.dataset.busy) return;
    if (editorDirty && editor && form !== editor && form.closest(".side-panel")) {
      showMessage("Алдымен жазбадағы өзгерістерді сақтаңыз.");
      return;
    }
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) return;
    const { body, contentType } = makeBody(form);
    const headers = { "X-CSRF-Token": csrf };
    if (contentType) headers["Content-Type"] = contentType;
    const button = event.submitter ?? form.querySelector("button");
    form.dataset.busy = "true";
    button.disabled = true;
    feedback.hidden = true;
    try {
      const response = await fetch(form.dataset.api, {
        method: form.dataset.method || "POST", headers, body,
      });
      const result = response.headers.get("content-type")?.includes("application/json")
        ? await response.json() : null;
      if (!response.ok) {
        showMessage(errorMessage(result));
        return;
      }
      if (form.dataset.next) {
        location.assign(form.dataset.next.replace("{id}", String(result?.id)));
      } else if (form.dataset.success) {
        editorDirty = false;
        showMessage(form.dataset.success, false);
      } else {
        location.reload();
      }
    } catch {
      showMessage("Серверге қосылу мүмкін болмады. Қайта көріңіз.");
    } finally {
      delete form.dataset.busy;
      button.disabled = false;
    }
  });
}

const audience = document.getElementById("audience");
if (audience) {
  const updateAudience = () => {
    for (const label of document.querySelectorAll("[data-audience]")) {
      const active = label.dataset.audience === audience.value;
      const select = label.querySelector("select");
      label.hidden = !active;
      select.disabled = !active;
      select.required = active;
    }
  };
  audience.addEventListener("change", updateAudience);
  updateAudience();
}

for (const form of document.querySelectorAll(".user-form")) {
  const role = form.elements.role;
  const group = form.elements.group_id;
  const updateGroup = () => {
    group.disabled = role.value !== "student";
    if (group.disabled) group.value = "";
  };
  role.addEventListener("change", updateGroup);
  updateGroup();
}
