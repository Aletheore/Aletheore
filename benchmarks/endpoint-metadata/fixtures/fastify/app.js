const fastify = require('fastify')();

fastify.decorate('authenticate', async (request, reply) => {
  try {
    await request.jwtVerify();
  } catch (err) {
    reply.code(401).send(err);
  }
});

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
