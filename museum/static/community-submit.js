(() => {
  const key = "museum:studio-work";
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return;
    const value = JSON.parse(raw);
    const dataUrl = typeof value === "string" ? value : (value.image || value.dataUrl);
    const match = /^data:image\/png;base64,([A-Za-z0-9+/=]+)$/.exec(dataUrl || "");
    if (!match || match[1].length > 16_000_000) throw new Error("The saved studio image is invalid or too large.");
    const bytes = Uint8Array.from(atob(match[1]), char => char.charCodeAt(0));
    const file = new File([bytes], "studio-work.png", { type: "image/png" });
    const transfer = new DataTransfer();
    transfer.items.add(file);
    document.querySelector("#submission-media").files = transfer.files;
    if (value.source_slug) document.querySelector("#submission-parent").value ||= value.source_slug;
    if (value.character_slug || value.entry_slug) document.querySelector("#submission-character").value ||= value.character_slug || value.entry_slug;
    if (value.source_permission) document.querySelector("#source-permission-confirm").checked = true;
    if (value.license) document.querySelector("#submission-license").value = value.license;
    document.querySelector("#created-with-ai").value = value.created_with_ai ? "yes" : "no";
    if (value.title) document.querySelector("#submission-title").value ||= value.title.slice(0, 180);
    if (value.body) document.querySelector("#submission-body").value ||= value.body.slice(0, 12000);
    const status = document.querySelector("#studio-import-status");
    status.textContent = "Studio image attached. Review the title, description, source, and license before submitting.";
    if (value.source_allow_remix === false) status.textContent += " The source does not allow derivative works.";
    if (value.source_allow_story === false) status.textContent += " The source does not allow stories.";
  } catch (error) {
    const status = document.querySelector("#studio-import-status");
    if (status) status.textContent = error.message;
  }
})();
