const express = require('express');
const passport = require('passport');
const app = express();
const router = express.Router();

function requireAuth(req, res, next) { next(); }
function rateLimit(req, res, next) { next(); }

app.get('/health', (req, res) => res.status(200).send('ok'));

router.get('/public', (req, res) => res.json([]));
router.get('/me', requireAuth, (req, res) => res.json({}));
router.get('/jwt', passport.authenticate('jwt', { session: false }), (req, res) => res.json({}));
router.post('/items', requireAuth, rateLimit, (req, res) => res.status(201).json({}));
router.delete('/items/:id', requireAuth, (req, res) => res.sendStatus(204));
router.get('/items/:id', (req, res) => res.status(404).json({ error: 'missing' }));

app.use('/api', router);
module.exports = app;
