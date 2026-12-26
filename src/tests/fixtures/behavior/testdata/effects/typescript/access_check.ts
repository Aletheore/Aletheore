import { UseGuards, Controller } from "@nestjs/common";
@Controller("a")
export class A {
  @UseGuards(AuthGuard)  // effect: login
  @Roles("admin")  // effect: role admin
  get() { return 1; }
  @Memo("admin")  // not an effect
  other() { return 1; }
}
