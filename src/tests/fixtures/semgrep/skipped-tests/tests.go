func TestDisabled(t *testing.T) {
    t.Skip() // ruleid: test-skipped-without-reason
}
func TestExplained(t *testing.T) { t.Skip("waiting for #123") }
