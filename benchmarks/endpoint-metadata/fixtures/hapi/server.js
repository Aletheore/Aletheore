const Hapi = require('@hapi/hapi');

const init = async () => {
  const server = Hapi.server({ port: 3000 });
  await server.register(require('@hapi/jwt'));
  server.auth.strategy('jwt', 'jwt', { keys: 'secret' });

  server.route({ method: 'GET', path: '/health', options: { auth: false }, handler: () => 'ok' });
  server.route({ method: 'GET', path: '/me', options: { auth: 'jwt' }, handler: () => ({}) });
  server.route({
    method: 'POST',
    path: '/items',
    options: { auth: { strategy: 'jwt', scope: ['admin'] } },
    handler: (request, h) => h.response({}).code(201),
  });
  server.route({ method: 'GET', path: '/plain', handler: () => 'plain' });
  await server.start();
};
init();
