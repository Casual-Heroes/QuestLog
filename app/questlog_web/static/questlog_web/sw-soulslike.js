// QuestLog SoulsLike Run Tracker - Service Worker
// Minimal worker required for PWA installability.
//
// Do not add a catch-all fetch handler here. This worker controls every page
// under /soulslike/, including the builder. Intercepting requests from those
// pages also intercepts third-party CSS and JavaScript. Fetching those assets
// from the worker is restricted by the worker's connect-src policy and can
// prevent the builder from initializing.

self.addEventListener('install', event => {
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(names => Promise.all(
        names
          .filter(name => name.startsWith('ql-soulslike-'))
          .map(name => caches.delete(name))
      ))
      .then(() => self.clients.claim())
  );
});
