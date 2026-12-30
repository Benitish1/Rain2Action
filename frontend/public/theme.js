// Apply the saved theme before first paint so there is no light flash.
// A separate file because the content security policy does not allow inline scripts.
try {
  document.documentElement.dataset.theme =
    localStorage.getItem('r2a-theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
} catch (e) {}
