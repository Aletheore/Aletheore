import { Controller, Delete, Get, Post } from '@nestjs/common';

@Controller('items')
export class ItemsController {
  @Get()
  list() { return []; }

  @Post()
  create() { return {}; }

  @Delete(':id')
  remove() { return {}; }
}
