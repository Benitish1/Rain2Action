/** Shrink a photo before upload: phone pictures are 3 to 8 MB, which is slow and costly on mobile data. */
export async function shrinkPhoto(file: File, max = 1600): Promise<Blob> {
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' })
    const scale = Math.min(1, max / Math.max(bmp.width, bmp.height))
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * scale)
    c.height = Math.round(bmp.height * scale)
    c.getContext('2d')!.drawImage(bmp, 0, 0, c.width, c.height)
    bmp.close()
    const out = await new Promise<Blob | null>((ok) => c.toBlob(ok, 'image/jpeg', 0.82))
    return out ?? file
  } catch {
    return file // the server checks the file again and explains what is wrong with it
  }
}
