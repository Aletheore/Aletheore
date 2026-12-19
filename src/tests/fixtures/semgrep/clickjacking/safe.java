response.setHeader("X-Frame-Options", "SAMEORIGIN"); // ok: x-frame-options-protection-disabled
response.setHeader("Content-Security-Policy", "frame-ancestors 'self'"); // ok: x-frame-options-protection-disabled
