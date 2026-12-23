import { IsEmail, Min } from "class-validator";
export class In {
  @IsEmail() email: string;  // effect: pattern email
  @Min(1) amount: number;  // effect: range amount
  name: string;  // not an effect
}
