"""No artifact output: require owned foreground fullscreen + synthetic palette."""
def inspect_pattern(image,owned_foreground_fullscreen):
    colors=((17,213,94),(242,42,176),(37,98,231))
    counts=[0,0,0];background=known=total=0
    for y in range(0,image.height(),5):
        for x in range(0,image.width(),5):
            pixel=image.pixelColor(x,y);rgb=(pixel.red(),pixel.green(),pixel.blue());total+=1
            near=lambda wanted:all(abs(a-v)<=14 for a,v in zip(rgb,wanted))
            bg=near((20,34,56));background+=bg;classified=bg or near((224,239,248)) or near((255,255,255))
            # Text antialiasing blends foreground with this exact background.
            # Recognize that line in color space, not arbitrary screen colors.
            for foreground in ((224,239,248),(255,255,255)):
                alpha=(rgb[0]-20)/(foreground[0]-20)
                if 0<=alpha<=1 and all(abs(rgb[i]-(base+alpha*(foreground[i]-base)))<=10 for i,base in enumerate((20,34,56))):classified=True
            for i,color in enumerate(colors):
                if near(color):counts[i]+=1;classified=True
            known+=classified
    summary={'background_ratio':round(background/max(1,total),4),'controlled_palette_ratio':round(known/max(1,total),4),
        'marker_counts':counts,'owned_foreground_fullscreen':bool(owned_foreground_fullscreen)}
    valid=(bool(owned_foreground_fullscreen) and background/max(1,total)>=.75 and known/max(1,total)>=.94 and all(n>20 for n in counts))
    return valid,summary
