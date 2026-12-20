const fastify = require('fastify')();

fastify.decorate('authenticate', async (request, reply) => {});

fastify.get('/health', async () => ({ ok: true }));

fastify.get('/me', { onRequest: [fastify.authenticate] }, async () => ({}));

fastify.post('/items', {
  preHandler: [fastify.authenticate],
  schema: { response: { 201: { type: 'object' } } },
}, async (request, reply) => {
  reply.code(201);
  return {};
});

fastify.delete('/items/:id', { preHandler: [fastify.authenticate] }, async (request, reply) => {
  reply.code(204).send();
});

module.exports = fastify;
