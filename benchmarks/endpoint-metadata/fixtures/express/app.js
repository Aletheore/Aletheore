const express = require('express');
const passport = require('passport');
const app = express();
const router = express.Router();

function requireAuth(req, res, next) {
  const token = (req.headers.authorization || '').replace('Bearer ', '');
  const user = verifyToken(token);
  if (!user) return res.status(401).json({ error: 'unauthorized' });
  req.user = user;
  next();
}
function optionalAuth(req, res, next) {
  const token = req.headers.authorization;
  if (!token) return next();
  req.user = verifyToken(token);
  next();
}
function csrfProtection(req, res, next) {
  if (req.body._csrf !== req.session.csrf) return res.status(403).send('bad csrf token');
  next();
}
function rateLimit(req, res, next) { counter.hit(req.ip) ? res.status(429).end() : next(); }

app.get('/health', (req, res) => res.status(200).send('ok'));

router.get('/public', (req, res) => res.json([]));
router.get('/me', requireAuth, (req, res) => res.json({}));
router.get('/jwt', passport.authenticate('jwt', { session: false }), (req, res) => res.json({}));
router.post('/items', requireAuth, rateLimit, (req, res) => res.status(201).json({}));
router.delete('/items/:id', requireAuth, (req, res) => res.sendStatus(204));
router.get('/feed', optionalAuth, (req, res) => res.json([]));
router.post('/form', csrfProtection, (req, res) => res.json({}));
router.get('/items/:id', (req, res) => res.status(404).json({ error: 'missing' }));

app.use('/api', router);
module.exports = app;
