# Review a plate from design through slice

- Trace object IDs, units, transforms, material assignments and pause
  heights across packing, slicing and the viewer. A re-pack or overlapping
  edit must not silently drop a part, a hardware insert or a guide step.
- Check the actual printer, nozzle, plate and spool selection behind each
  preflight result. If a check cannot run, distinguish that from a pass in
  both machine-readable output and the guide.
- Check that failure or cancellation leaves the original design intact.
  Look for a stale successful slice being presented as the result of a
  later failed attempt. Use synthetic fixtures to describe the mismatch.

For a finding, give the input and the observable difference in the plate,
guide or preflight output.
