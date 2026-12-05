const password = document.getElementById("shared-password");
const showPassword = document.getElementById("show-password");

showPassword.addEventListener("change", () => {
    password.type = showPassword.checked ? "text" : "password";
});
document.getElementById("password-visibility").hidden = false;
