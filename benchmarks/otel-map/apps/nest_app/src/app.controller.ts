import { Controller, Get, Post, HttpCode } from "@nestjs/common";

@Controller()
export class AppController {
  static file = "src/app.controller.ts";

  @Get()
  index() {
    return { ok: true };
  }

  @Get("health")
  health() {
    return { ok: true };
  }

  @Post("orders")
  @HttpCode(201)
  createOrder() {
    return { created: true };
  }
}
