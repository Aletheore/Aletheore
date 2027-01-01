package a

type In struct {
	Name   string `validate:"required"`  // effect: required Name
	Amount int    `binding:"min=1,max=10"`  // effect: range Amount
	Size   int    `json:"size"`  // not an effect
}
