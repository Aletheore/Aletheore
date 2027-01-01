package sample
import "sort"
func process(values []int, rows []int) {
    for range rows {
        sort.Ints(values) // ruleid: go-sort-inside-loop
    }
    sort.Ints(values)
}
