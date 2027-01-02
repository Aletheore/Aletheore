import { Body, Controller, Delete, Get, HttpCode, Param, Post, UseGuards } from '@nestjs/common';
import { AuthGuard } from '@nestjs/passport';
import { RolesGuard } from './roles.guard';
import { CreateItemDto } from './create-item.dto';
import { Item } from './item.entity';

@Controller('items')
export class ItemsController {
  @Get()
  findAll(): Item[] {
    return [];
  }

  @Get(':id')
  @UseGuards(AuthGuard('jwt'))
  findOne(@Param('id') id: string): Item {
    return new Item();
  }

  @Post()
  @HttpCode(201)
  @UseGuards(AuthGuard('jwt'), RolesGuard)
  create(@Body() dto: CreateItemDto): Item {
    return new Item();
  }

  @Delete(':id')
  @HttpCode(204)
  @UseGuards(RolesGuard)
  remove(@Param('id') id: string): void {}
}
