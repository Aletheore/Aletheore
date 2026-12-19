import { Controller, Get, Param } from "@nestjs/common";

@Controller("api/v1/items")
export class ItemsController {
  static file = "src/items.controller.ts";

  @Get()
  listItems() {
    return { items: [] };
  }

  @Get(":id")
  getItem(@Param("id") id: string) {
    return { id };
  }
}

@Controller("files")
export class FilesController {
  static file = "src/items.controller.ts";

  @Get("*name")
  getFile(@Param("name") name: string) {
    return { name };
  }
}
