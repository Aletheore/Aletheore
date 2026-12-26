public class Tests {
    [Fact(Skip = "")] // ruleid: test-skipped-without-reason
    public void Disabled() {}
    [Fact(Skip = "blocked by #123")]
    public void Explained() {}
}
