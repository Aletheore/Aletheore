import jakarta.validation.constraints.*;
class In {
  @NotNull String name;  // effect: required name
  @Min(1) int amount;  // effect: range amount
  @Column int size;  // not an effect
}
