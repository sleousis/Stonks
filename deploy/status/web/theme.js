// Stonks status: apply the saved theme before the first paint. The theme
// button in status.js writes the cookie; with no cookie the OS decides.
(function () {
  var m = document.cookie.match(/(?:^|;\s*)theme=(dark|light)(?:;|$)/);
  if (m) document.documentElement.setAttribute('data-theme', m[1]);
})();
