import "reflect-metadata";
import { CallHandler, ExecutionContext, Injectable, Module, NestInterceptor } from "@nestjs/common";
import { APP_INTERCEPTOR, NestFactory } from "@nestjs/core";
import { AppController } from "./app.controller";
import { FilesController, ItemsController } from "./items.controller";
import { UsersController } from "./users.controller";

/** Ground truth from Nest's own dispatch: an interceptor runs only once a route and handler were chosen. */
@Injectable()
class Truth implements NestInterceptor {
  intercept(context: ExecutionContext, next: CallHandler) {
    const http = context.switchToHttp();
    const req = http.getRequest();
    const res = http.getResponse();
    res.setHeader("X-Truth-Route", req.route.path);
    res.setHeader("X-Truth-Handler", context.getHandler().name);
    res.setHeader("X-Truth-File", (context.getClass() as any).file);
    return next.handle();
  }
}

@Module({
  controllers: [AppController, UsersController, ItemsController, FilesController],
  providers: [{ provide: APP_INTERCEPTOR, useClass: Truth }],
})
class AppModule {}

async function main() {
  const app = await NestFactory.create(AppModule, { logger: false });
  await app.listen(Number(process.argv[2]), "127.0.0.1");
  process.on("SIGINT", () => (process as any).emit("otel-flush"));
}
main();
