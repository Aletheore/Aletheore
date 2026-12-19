import { Controller, Delete, Get, Param } from "@nestjs/common";

@Controller("users")
export class UsersController {
  static file = "src/users.controller.ts";

  @Get("me")
  me() {
    return { me: true };
  }

  @Get(":id")
  getUser(@Param("id") id: string) {
    return { id };
  }

  @Get(":uid/posts/:pid")
  getPost(@Param("uid") uid: string, @Param("pid") pid: string) {
    return { uid, pid };
  }

  @Delete(":uid/posts/:pid")
  deletePost(@Param("uid") uid: string, @Param("pid") pid: string) {
    return { uid, pid };
  }
}
