class Tests
  it "disabled" do
    skip # ruleid: test-skipped-without-reason
  end
  it "explained" do
    skip "blocked by issue #123"
  end
end
