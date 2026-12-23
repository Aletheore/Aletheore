use validator::Validate;
#[derive(Validate)]
struct In {
    #[validate(range(min = 1, max = 10))]  // effect: range amount
    amount: i32,
    #[serde(rename = "s")]  // not an effect
    size: i32,
}
