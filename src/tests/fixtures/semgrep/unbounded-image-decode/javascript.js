const sharp = require("sharp");
const output = await sharp(upload).resize(800).toBuffer(); // ruleid: unbounded-image-decode
