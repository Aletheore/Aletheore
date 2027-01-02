import { MiddlewareConsumer, Module, NestModule, RequestMethod } from '@nestjs/common';
import { AuthMiddleware } from './auth.middleware';
import { ItemsController } from './items.controller';

@Module({ controllers: [ItemsController] })
export class ItemsModule implements NestModule {
  configure(consumer: MiddlewareConsumer) {
    consumer
      .apply(AuthMiddleware)
      .forRoutes({ path: 'items', method: RequestMethod.POST }, { path: 'items/:id', method: RequestMethod.DELETE });
  }
}
