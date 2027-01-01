class SwallowedException
{
    void Swallowed()
    {
        try { Operation(); } catch (System.Exception error) {} // ruleid: csharp-swallowed-exception
    }

    void Handled()
    {
        try { Operation(); } catch (System.Exception error) { Log(error); } // ok: csharp-swallowed-exception
    }
}
