using System.ComponentModel.DataAnnotations;
class In {
  [Required] public string Name { get; set; }  // effect: required Name
  [Range(1, 10)] public int Amount { get; set; }  // effect: range Amount
  public int Size { get; set; }  // not an effect
}
