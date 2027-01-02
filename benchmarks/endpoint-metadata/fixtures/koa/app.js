const Koa = require('koa');
const Router = require('@koa/router');
const jwt = require('koa-jwt');
const app = new Koa();
const router = new Router();

const logRequest = async (ctx, next) => { await next(); };

router.get('/health', (ctx) => { ctx.status = 200; ctx.body = 'ok'; });
router.get('/me', jwt({ secret: 'shhh' }), (ctx) => { ctx.body = {}; });
router.post('/items', jwt({ secret: 'shhh' }), logRequest, (ctx) => { ctx.status = 201; ctx.body = {}; });
router.get('/items/:id', (ctx) => { ctx.status = 404; });

app.use(router.routes());
module.exports = app;
