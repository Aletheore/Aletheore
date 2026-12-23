import jakarta.validation.constraints.*
class In(
  @field:NotBlank val name: String,  // effect: required name
  @field:Max(10) val amount: Int,  // effect: range amount
  val size: Int,  // not an effect
)
