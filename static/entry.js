const entryForm = document.getElementById("new-entry");
const entryFields = [...entryForm.querySelectorAll('.field-grid input:not([type="checkbox"])')];
const saveEntry = entryForm.querySelector('button[type="submit"]');

entryForm.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.isComposing) return;
    const index = entryFields.indexOf(event.target);
    if (index === -1) return;
    event.preventDefault();
    if (!event.repeat) (entryFields[index + 1] || saveEntry).focus();
});
