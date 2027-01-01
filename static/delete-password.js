const deletionPasswords = document.querySelectorAll('input[name="delete_password"]');

function clearDeletionPasswords() {
    for (const input of deletionPasswords) {
        input.value = "";
    }
}

for (const input of deletionPasswords) {
    const confirmation = input.closest("details");
    if (confirmation) {
        confirmation.addEventListener("toggle", () => {
            input.value = "";
        });
    }
}

clearDeletionPasswords();
window.addEventListener("pageshow", clearDeletionPasswords);
