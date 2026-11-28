self.addEventListener('push', event => {
  const {tag} = event.data ? event.data.json() : {};
  event.waitUntil(self.registration.showNotification('班务助手', {body:'你有一项待处理的班级任务。',tag}));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(clients.openWindow('/tasks/'));
});
